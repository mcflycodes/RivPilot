#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_3340371771934861605);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_5330266366073462260);
void pose_H_mod_fun(double *state, double *out_4688789732898684536);
void pose_f_fun(double *state, double dt, double *out_5484149369298258411);
void pose_F_fun(double *state, double dt, double *out_8872808891493047504);
void pose_h_4(double *state, double *unused, double *out_4259153792025137525);
void pose_H_4(double *state, double *unused, double *out_3511515151074540231);
void pose_h_10(double *state, double *unused, double *out_5361360575224554582);
void pose_H_10(double *state, double *unused, double *out_1799876094351126338);
void pose_h_13(double *state, double *unused, double *out_7293962001038002255);
void pose_H_13(double *state, double *unused, double *out_7324597714318310456);
void pose_h_14(double *state, double *unused, double *out_2178582595346282582);
void pose_H_14(double *state, double *unused, double *out_7474756007414024760);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}
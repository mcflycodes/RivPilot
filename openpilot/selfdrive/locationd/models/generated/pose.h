#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_1751778352317135579);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_529235350201985894);
void pose_H_mod_fun(double *state, double *out_4557385761740263091);
void pose_f_fun(double *state, double dt, double *out_5260140527280811985);
void pose_F_fun(double *state, double dt, double *out_3012278253601338580);
void pose_h_4(double *state, double *unused, double *out_3783799793681473477);
void pose_H_4(double *state, double *unused, double *out_4876373892055604033);
void pose_h_10(double *state, double *unused, double *out_8293643465440972551);
void pose_H_10(double *state, double *unused, double *out_1235019646352588323);
void pose_h_13(double *state, double *unused, double *out_3643932943635068476);
void pose_H_13(double *state, double *unused, double *out_1664100066723271232);
void pose_h_14(double *state, double *unused, double *out_214268284099655683);
void pose_H_14(double *state, double *unused, double *out_913133035716119504);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}
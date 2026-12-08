#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_8598184127918071130);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_7080697599154727565);
void pose_H_mod_fun(double *state, double *out_166049590352328040);
void pose_f_fun(double *state, double dt, double *out_6803389042554360622);
void pose_F_fun(double *state, double dt, double *out_7444285077001022526);
void pose_h_4(double *state, double *unused, double *out_1307537159848172269);
void pose_H_4(double *state, double *unused, double *out_9110411256410149382);
void pose_h_10(double *state, double *unused, double *out_7629708242226541836);
void pose_H_10(double *state, double *unused, double *out_859716409343433017);
void pose_h_13(double *state, double *unused, double *out_2408723396678714707);
void pose_H_13(double *state, double *unused, double *out_5898137431077816581);
void pose_h_14(double *state, double *unused, double *out_2449390016345453686);
void pose_H_14(double *state, double *unused, double *out_5147170400070664853);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}
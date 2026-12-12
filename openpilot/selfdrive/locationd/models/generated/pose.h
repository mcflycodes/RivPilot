#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_7289898243641947259);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_4916988739356334966);
void pose_H_mod_fun(double *state, double *out_3968792597216084608);
void pose_f_fun(double *state, double dt, double *out_7044522061089307994);
void pose_F_fun(double *state, double dt, double *out_3356707536384389222);
void pose_h_4(double *state, double *unused, double *out_1709927411175807614);
void pose_H_4(double *state, double *unused, double *out_2913280046878528883);
void pose_h_10(double *state, double *unused, double *out_16409649234438524);
void pose_H_10(double *state, double *unused, double *out_6885326890608187859);
void pose_h_13(double *state, double *unused, double *out_4669164287101945031);
void pose_H_13(double *state, double *unused, double *out_6125553872210861684);
void pose_h_14(double *state, double *unused, double *out_2959380713717347066);
void pose_H_14(double *state, double *unused, double *out_6876520903218013412);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}